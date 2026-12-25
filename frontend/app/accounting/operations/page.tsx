'use client'
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, endpoints } from '@lib/api-client'
import { Sidebar } from '@/components/layout/sidebar'

interface ReviewTask {
  task_id: string
  source_type: string
  source_document_id: string
  line_number: number
  operation_date?: string | null
  direction?: 'in' | 'out' | null
  amount?: number | null
  counterparty?: string | null
  purpose?: string | null
  contract_number?: string | null
  payment_type?: string | null
  deal_id?: string | null
  contour?: 'white' | 'grey' | null
  contour_source?: 'rule' | 'user' | null
  question_code?: string | null
  question_text?: string | null
  status: string
}

const STATUS_LABEL: Record<string, string> = {
  needs_review: 'Нужен разбор',
  pending_question: 'Ждёт ответа',
  resolved: 'Разобрано',
  dismissed: 'Отклонено',
}

const SOURCE_LABEL: Record<string, string> = {
  bank_statement: 'Выписка банка',
  payment_order: 'Платёжное поручение',
  receipt: 'Чек',
  manual: 'Ручной ввод',
}

const CONTOUR_LABEL: Record<string, string> = {
  white: 'Белая',
  grey: 'Серая',
}

function fmtMoney(v?: number | null) {
  if (v === null || v === undefined) return '—'
  return Number(v).toLocaleString('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + ' ₽'
}

function Skeleton() {
  return (
    <div className="space-y-2" aria-hidden>
      {Array.from({ length: 4 }).map((_, i) => (
        <div key={i} className="h-20 animate-pulse rounded-lg bg-gray-100" />
      ))}
    </div>
  )
}

function TaskCard({
  task,
  answering,
  onAnswer,
}: {
  task: ReviewTask
  answering: string | null
  onAnswer: (taskId: string, payload: Record<string, unknown>) => void
}) {
  const [dealIdInput, setDealIdInput] = useState(task.deal_id ?? '')
  const isOpen = task.status !== 'resolved' && task.status !== 'dismissed'
  const needsContour = isOpen && !task.contour
  const needsDeal = isOpen && task.question_code === 'link_deal' && !task.deal_id
  const busy = answering === task.task_id

  return (
    <div className="rounded-xl border bg-white p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-sm font-medium">
            {SOURCE_LABEL[task.source_type] ?? task.source_type}
            {task.operation_date ? ` · ${task.operation_date}` : ''}
            {` · строка ${task.line_number}`}
          </p>
          <p className="text-xs text-gray-500 break-all">
            Документ: {task.source_document_id}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="rounded-full bg-gray-100 px-2 py-0.5 text-xs text-gray-700">
            {STATUS_LABEL[task.status] ?? task.status}
          </span>
          {task.contour && (
            <span
              className={`rounded-full px-2 py-0.5 text-xs ${
                task.contour === 'white'
                  ? 'bg-emerald-50 text-emerald-800'
                  : 'bg-amber-50 text-amber-800'
              }`}
            >
              {CONTOUR_LABEL[task.contour]}
              {task.contour_source === 'rule' ? ' (по правилу)' : ''}
            </span>
          )}
        </div>
      </div>

      <dl className="mt-3 grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
        <div className="flex gap-2">
          <dt className="text-gray-500">Сумма:</dt>
          <dd className="font-medium">
            {fmtMoney(task.amount)}
            {task.direction === 'in' ? ' (поступление)' : task.direction === 'out' ? ' (списание)' : ''}
          </dd>
        </div>
        <div className="flex gap-2">
          <dt className="text-gray-500">Контрагент:</dt>
          <dd className="min-w-0 break-words">{task.counterparty || '—'}</dd>
        </div>
        {task.payment_type && (
          <div className="flex gap-2">
            <dt className="text-gray-500">Способ:</dt>
            <dd>{task.payment_type}</dd>
          </div>
        )}
        {task.contract_number && (
          <div className="flex gap-2">
            <dt className="text-gray-500">Договор:</dt>
            <dd>{task.contract_number}</dd>
          </div>
        )}
        {task.deal_id && (
          <div className="flex gap-2">
            <dt className="text-gray-500">Сделка:</dt>
            <dd className="break-all">{task.deal_id}</dd>
          </div>
        )}
      </dl>

      {task.purpose && <p className="mt-2 text-sm text-gray-700 break-words">{task.purpose}</p>}
      {task.question_text && isOpen && (
        <p className="mt-2 rounded-lg bg-blue-50 p-2 text-sm text-blue-900">{task.question_text}</p>
      )}

      {needsContour && (
        <div className="mt-3 flex flex-wrap gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={() => onAnswer(task.task_id, { contour: 'white' })}
            className="min-h-10 rounded-lg bg-emerald-600 px-3 text-sm text-white hover:bg-emerald-700 disabled:opacity-50"
          >
            Белая бухгалтерия
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => onAnswer(task.task_id, { contour: 'grey' })}
            className="min-h-10 rounded-lg bg-amber-600 px-3 text-sm text-white hover:bg-amber-700 disabled:opacity-50"
          >
            Серая бухгалтерия
          </button>
        </div>
      )}

      {needsDeal && (
        <div className="mt-3 flex flex-col gap-2 sm:flex-row">
          <input
            value={dealIdInput}
            onChange={(e) => setDealIdInput(e.target.value)}
            placeholder="ID сделки"
            aria-label="ID сделки для привязки"
            className="min-w-0 flex-1 rounded-lg border px-3 py-2 text-sm"
          />
          <button
            type="button"
            disabled={busy || !dealIdInput.trim()}
            onClick={() => onAnswer(task.task_id, { deal_id: dealIdInput.trim() })}
            className="min-h-10 rounded-lg bg-gray-900 px-3 text-sm text-white hover:bg-gray-800 disabled:opacity-50"
          >
            Привязать к сделке
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => onAnswer(task.task_id, { status: 'resolved' })}
            className="min-h-10 rounded-lg border px-3 text-sm text-gray-700 hover:bg-gray-50 disabled:opacity-50"
          >
            Закрыть без сделки
          </button>
        </div>
      )}
    </div>
  )
}

export default function AccountingOperationsPage() {
  const [answering, setAnswering] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)

  const tasks = useQuery<{ items: ReviewTask[]; total: number }>({
    queryKey: ['operation-review-tasks'],
    queryFn: () => api.get(endpoints.operationReviewTasks),
    retry: 1,
  })

  const uncreated = useQuery<{ items: ReviewTask[]; total: number }>({
    queryKey: ['operation-uncreated-deals'],
    queryFn: () => api.get(endpoints.operationUncreatedDeals),
    retry: 1,
  })

  const onAnswer = async (taskId: string, payload: Record<string, unknown>) => {
    setAnswering(taskId)
    setActionError(null)
    try {
      await api.post(endpoints.operationReviewAnswer(taskId), payload)
      await Promise.all([tasks.refetch(), uncreated.refetch()])
    } catch (e) {
      setActionError(e instanceof Error ? e.message : 'Не удалось сохранить ответ')
    } finally {
      setAnswering(null)
    }
  }

  const failed = tasks.error || uncreated.error
  const openTasks = tasks.data?.items ?? []
  const uncreatedItems = uncreated.data?.items ?? []

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 overflow-auto p-4 md:p-6">
        <h1 className="text-2xl font-bold">Разбор операций</h1>
        <p className="mt-1 text-sm text-gray-500">
          Минизадачи по ранее не проведённым операциям: что за операция, относится ли к сделке,
          контур учёта (белая/серая). Ниже — поступления без созданной сделки.
        </p>

        {failed ? (
          <div className="mt-6 rounded-lg border border-red-200 bg-red-50 p-4">
            <p className="text-sm text-red-800">Не удалось загрузить данные разбора операций.</p>
            <button
              type="button"
              onClick={() => {
                tasks.refetch()
                uncreated.refetch()
              }}
              className="mt-3 rounded-md bg-red-600 px-3 py-2 text-sm font-medium text-white hover:bg-red-700"
            >
              Повторить
            </button>
          </div>
        ) : null}

        {actionError && (
          <div role="alert" className="mt-4 rounded-lg border border-red-200 bg-red-50 p-3">
            <p className="text-sm text-red-800">{actionError}</p>
          </div>
        )}

        <section className="mt-6">
          <h2 className="text-sm font-semibold text-gray-700">
            Минизадачи{tasks.data ? ` (${tasks.data.total})` : ''}
          </h2>
          <div className="mt-3 space-y-3">
            {tasks.isLoading ? (
              <Skeleton />
            ) : openTasks.length ? (
              openTasks.map((task) => (
                <TaskCard key={task.task_id} task={task} answering={answering} onAnswer={onAnswer} />
              ))
            ) : (
              <p className="rounded-xl border bg-white p-4 text-sm text-gray-500">
                Открытых минизадач нет.
              </p>
            )}
          </div>
        </section>

        <section className="mt-8">
          <h2 className="text-sm font-semibold text-gray-700">
            Несозданные сделки — поступления без сделки
            {uncreated.data ? ` (${uncreated.data.total})` : ''}
          </h2>
          <div className="mt-3 space-y-3">
            {uncreated.isLoading ? (
              <Skeleton />
            ) : uncreatedItems.length ? (
              uncreatedItems.map((task) => (
                <TaskCard key={`u-${task.task_id}`} task={task} answering={answering} onAnswer={onAnswer} />
              ))
            ) : (
              <p className="rounded-xl border bg-white p-4 text-sm text-gray-500">
                Поступлений без сделки нет.
              </p>
            )}
          </div>
        </section>
      </main>
    </div>
  )
}
