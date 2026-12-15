'use client'
import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '@lib/api-client'
import { label } from '@/lib/i18n'
import { DOCUMENT_LIFECYCLE } from '@/lib/i18n/codes'

interface CopilotDrawerProps {
  dealId?: string
}

interface Requirement {
  package_id: string
  requirement_id: string
  document_role: string
  status: string
  verified?: boolean
  is_required?: boolean
  document_id?: string
  label?: string
  name?: string
  title?: string
}

const SUGGESTIONS = [
  'Каких документов не хватает?',
  'Что уже проверено?',
  'Какие документы в работе?',
]

/**
 * Deal assistant. The new backend has no free-form chat endpoint, so this panel
 * answers document questions from the deal requirement packages it can actually
 * read — no invented text, no fake model.
 */
export function CopilotDrawer({ dealId }: CopilotDrawerProps) {
  const [query, setQuery] = useState('')
  const [answer, setAnswer] = useState<string | null>(null)

  const { data: requirements, isLoading } = useQuery<Requirement[]>({
    queryKey: ['deal-requirements', dealId],
    queryFn: () => api.get(`/api/v1/deals/${dealId}/requirements`),
    enabled: !!dealId,
  })

  const items = useMemo(() => (Array.isArray(requirements) ? requirements : []), [requirements])

  // The backend's package statuses are not one fixed vocabulary yet
  // (missing/pending/attached/requested/uploaded/verified/waived), so only the
  // explicitly settled ones are treated as settled; everything else is still open.
  const isSettled = (r: Requirement) => r.verified === true || r.status === 'verified' || r.status === 'waived'
  const missing = items.filter((r) => r.is_required !== false && !isSettled(r) && !r.document_id)
  const inProgress = items.filter((r) => !isSettled(r) && !!r.document_id)
  const verified = items.filter(isSettled)

  const answerFor = (question: string) => {
    if (!dealId) return 'Откройте сделку, чтобы получить ответ по её документам.'
    if (isLoading) return 'Загружаю пакет документов…'
    if (!items.length) return 'По этой сделке пакет документов ещё не сформирован.'

    const list = (rows: Requirement[]) =>
      rows
        .map((r) => `• ${r.label ?? r.title ?? r.name ?? r.document_role ?? r.package_id} (${label(DOCUMENT_LIFECYCLE, r.status)})`)
        .join('\n')

    if (/не хватает|нет|отсутств|недоста/i.test(question)) {
      return missing.length
        ? `Не хватает ${missing.length} документ(ов):\n${list(missing)}`
        : 'Все обязательные документы на месте.'
    }
    if (/провер|готов|принят|загруж/i.test(question)) {
      return verified.length
        ? `Проверено ${verified.length} из ${items.length}:\n${list(verified)}`
        : 'Пока ни один документ не принят.'
    }
    if (/в работе|статус|этап/i.test(question)) {
      return inProgress.length
        ? `В работе ${inProgress.length}:\n${list(inProgress)}`
        : 'Нет документов в промежуточном статусе.'
    }
    return [
      `Всего в пакете: ${items.length}.`,
      `Принято: ${verified.length}, в работе: ${inProgress.length}, не хватает: ${missing.length}.`,
    ].join('\n')
  }

  return (
    <div className="flex h-full flex-col rounded-xl border bg-white">
      <div className="border-b p-3">
        <h3 className="text-sm font-semibold">Помощник по сделке</h3>
        <p className="text-xs text-gray-500">Отвечает по пакету документов сделки</p>
      </div>

      <div className="flex-1 space-y-3 overflow-auto p-3">
        {!answer &&
          SUGGESTIONS.map((s) => (
            <button
              key={s}
              type="button"
              onClick={() => {
                setQuery(s)
                setAnswer(answerFor(s))
              }}
              className="block w-full rounded-lg bg-gray-50 p-2 text-left text-xs hover:bg-gray-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gray-400"
            >
              {s}
            </button>
          ))}

        {answer && (
          <div className="rounded-lg bg-gray-50 p-3">
            <p className="whitespace-pre-wrap text-sm">{answer}</p>
          </div>
        )}
      </div>

      <div className="border-t p-3">
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            if (!query.trim()) return
            setAnswer(answerFor(query))
          }}
        >
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Спросите про документы…"
            aria-label="Вопрос по документам сделки"
            className="min-w-0 flex-1 rounded-lg border px-3 py-2 text-sm focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gray-400"
          />
          <button
            type="submit"
            className="min-h-11 rounded-lg bg-gray-900 px-3 py-2 text-sm text-white hover:bg-gray-800 disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gray-900"
          >
            Спросить
          </button>
        </form>
      </div>
    </div>
  )
}
