'use client'
import { useState } from 'react'
import { api, endpoints } from '@lib/api-client'

interface CopilotDrawerProps {
  dealId?: string
}

interface AssistantSource {
  type: string
  id?: string
  title?: string
}

interface AssistantResponse {
  answer: string
  sources: AssistantSource[]
  llm: {
    status: string
    provider?: string
    model?: string
    latency_ms?: number
    error?: string | null
  }
  correlation_id?: string
}

const SUGGESTIONS = [
  'Какие документы есть по сделке и каких не хватает?',
  'Какая сумма комиссии по сделке?',
  'Расскажи про объект и клиента этой сделки',
]

const SOURCE_LABEL: Record<string, string> = {
  deal: 'Сделка',
  property: 'Объект',
  client: 'Клиент',
  document: 'Документ',
  operation_review: 'Операция',
}

export function CopilotDrawer({ dealId }: CopilotDrawerProps) {
  const [query, setQuery] = useState('')
  const [result, setResult] = useState<AssistantResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  const ask = async (raw: string) => {
    const question = raw.trim()
    if (!question || loading) return
    setLoading(true)
    setError(null)
    try {
      const payload = dealId ? `По сделке ${dealId}: ${question}` : question
      const response = await api.post<AssistantResponse>(endpoints.assistantAsk, {
        question: payload,
      })
      setResult(response)
    } catch (e) {
      const message = e instanceof Error ? e.message : 'Не удалось получить ответ помощника'
      setError(message)
      setResult(null)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="flex h-full flex-col rounded-xl border bg-white">
      <div className="border-b p-3">
        <h3 className="text-sm font-semibold">Помощник по бухгалтерии</h3>
        <p className="text-xs text-gray-500">
          {dealId
            ? 'Спросите про сделку, комиссии, объект, клиента или документы'
            : 'Спросите про любую сделку, комиссии, объект, клиента или документ'}
        </p>
      </div>

      <div className="flex-1 space-y-3 overflow-auto p-3">
        {!result && !error && !loading &&
          SUGGESTIONS.map((s) => (
            <button
              key={s}
              type="button"
              onClick={() => {
                setQuery(s)
                void ask(s)
              }}
              className="block w-full rounded-lg bg-gray-50 p-2 text-left text-xs hover:bg-gray-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gray-400"
            >
              {s}
            </button>
          ))}

        {loading && (
          <div className="rounded-lg bg-gray-50 p-3">
            <p className="text-sm text-gray-500">Помощник анализирует данные…</p>
          </div>
        )}

        {error && (
          <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3">
            <p className="text-sm text-red-800">{error}</p>
          </div>
        )}

        {result && !loading && (
          <div className="space-y-2">
            <div className="rounded-lg bg-gray-50 p-3">
              <p className="whitespace-pre-wrap text-sm">{result.answer}</p>
            </div>
            {result.llm?.status === 'error' && (
              <p className="text-xs text-amber-700">
                LLM недоступна: ответ собран по данным карточек
                {result.llm.error ? ` (${result.llm.error})` : ''}.
              </p>
            )}
            {!!result.sources?.length && (
              <div className="rounded-lg border p-2">
                <p className="text-xs font-medium text-gray-600">Источники</p>
                <ul className="mt-1 space-y-1">
                  {result.sources.map((s, i) => (
                    <li key={`${s.type}-${s.id ?? i}`} className="text-xs text-gray-600">
                      {SOURCE_LABEL[s.type] ?? s.type}
                      {s.title ? `: ${s.title}` : ''}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
      </div>

      <div className="border-t p-3">
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            void ask(query)
          }}
        >
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Спросите про сделку, комиссии, документы…"
            aria-label="Вопрос помощнику по бухгалтерии"
            className="min-w-0 flex-1 rounded-lg border px-3 py-2 text-sm focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gray-400"
          />
          <button
            type="submit"
            disabled={loading || !query.trim()}
            className="min-h-11 rounded-lg bg-gray-900 px-3 py-2 text-sm text-white hover:bg-gray-800 disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gray-900"
          >
            {loading ? '…' : 'Спросить'}
          </button>
        </form>
      </div>
    </div>
  )
}
