'use client'
import { useQuery } from '@tanstack/react-query'
import { api, endpoints } from '@lib/api-client'
import { Sidebar } from '@/components/layout/sidebar'

interface ControlAction {
  action_id?: string
  id?: string
  action_type?: string
  target_system?: string
  status?: string
  created_at?: string
}

interface ControlStateItem {
  key?: string
  name?: string
  value?: string | number
  value_text?: string
  updated_at?: string
}

function Skeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className="space-y-2" aria-hidden>
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="h-12 animate-pulse rounded-lg bg-gray-100" />
      ))}
    </div>
  )
}

export default function OperationsPage() {
  const state = useQuery<{ items: ControlStateItem[] }>({
    queryKey: ['control-state'],
    queryFn: () => api.get(endpoints.operationsState),
    retry: 1,
  })

  const actions = useQuery<{ total: number; items: ControlAction[] }>({
    queryKey: ['control-actions'],
    queryFn: () => api.get(endpoints.operationsActions),
    retry: 1,
  })

  const metrics = useQuery<{ total: number; items: Record<string, unknown>[] }>({
    queryKey: ['control-metrics'],
    queryFn: () => api.get(endpoints.operationsMetrics),
    retry: 1,
  })

  const failed = state.error || actions.error || metrics.error

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 overflow-auto p-4 md:p-6">
        <h1 className="text-2xl font-bold">Операции</h1>
        <p className="mt-1 text-sm text-gray-500">
          Состояние контрольной панели, действия автоматики и метрики.
        </p>

        {failed ? (
          <div className="mt-6 rounded-lg border border-red-200 bg-red-50 p-4">
            <p className="text-sm text-red-800">Не удалось загрузить данные операций.</p>
            <button
              type="button"
              onClick={() => {
                state.refetch()
                actions.refetch()
                metrics.refetch()
              }}
              className="mt-3 rounded-md bg-red-600 px-3 py-2 text-sm font-medium text-white hover:bg-red-700 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-600"
            >
              Повторить
            </button>
          </div>
        ) : null}

        <div className="mt-6 grid gap-4 lg:grid-cols-2">
          <section className="rounded-xl border bg-white p-4">
            <h2 className="text-sm font-semibold text-gray-700">Состояние системы</h2>
            <div className="mt-3">
              {state.isLoading ? (
                <Skeleton rows={4} />
              ) : state.data?.items?.length ? (
                <dl className="divide-y">
                  {state.data.items.map((item) => (
                    <div key={String(item.key ?? item.name)} className="flex items-center justify-between py-2">
                      <dt className="text-sm text-gray-600">{item.key ?? item.name}</dt>
                      <dd className="text-sm font-medium tabular-nums">
                        {String(item.value_text ?? item.value ?? '—')}
                      </dd>
                    </div>
                  ))}
                </dl>
              ) : (
                <p className="text-sm text-gray-500">Система не отдала ни одного показателя.</p>
              )}
            </div>
          </section>

          <section className="rounded-xl border bg-white p-4">
            <h2 className="text-sm font-semibold text-gray-700">
              Действия автоматики{actions.data ? ` · ${actions.data.total}` : ''}
            </h2>
            <div className="mt-3">
              {actions.isLoading ? (
                <Skeleton rows={4} />
              ) : actions.data?.items?.length ? (
                <ul className="divide-y">
                  {actions.data.items.map((a, i) => (
                    <li key={String(a.action_id ?? a.id ?? i)} className="py-2">
                      <p className="text-sm font-medium">{a.action_type ?? 'Действие'}</p>
                      <p className="text-xs text-gray-500">
                        {a.target_system ?? '—'} · {a.status ?? '—'}
                      </p>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-sm text-gray-500">Автоматика ещё не выполняла действий.</p>
              )}
            </div>
          </section>
        </div>

        <section className="mt-4 rounded-xl border bg-white p-4">
          <h2 className="text-sm font-semibold text-gray-700">Метрики</h2>
          <div className="mt-3">
            {metrics.isLoading ? (
              <Skeleton rows={3} />
            ) : metrics.data?.items?.length ? (
              <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {metrics.data.items.map((m, i) => (
                  <li key={i} className="rounded-lg border p-3 text-sm">
                    {Object.entries(m).slice(0, 3).map(([k, v]) => (
                      <p key={k} className="truncate text-xs text-gray-500">
                        {k}: <span className="font-medium text-gray-800 tabular-nums">{String(v)}</span>
                      </p>
                    ))}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-gray-500">Метрик пока нет — они появятся после первых операций.</p>
            )}
          </div>
        </section>
      </main>
    </div>
  )
}
