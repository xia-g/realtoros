'use client'
import { useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { useQuery } from '@tanstack/react-query'
import Link from 'next/link'
import { api, endpoints, ApiError } from '@lib/api-client'
import { formatCurrency } from '@lib/utils'
import { useAuthStore } from '@/store/auth'
import { Sidebar } from '@/components/layout/sidebar'
import { RU, label } from '@/lib/i18n'
import { DEAL_STAGE } from '@/lib/i18n/codes'

type StageRow = { stage: string; count: number; amount: number }

type Overview = {
  tenant_id: string
  window_days: number
  scope: { visibility: 'organization' | 'own'; role: string }
  deals: {
    by_stage: StageRow[]
    open: { count: number; amount: number }
    won: { count: number; amount: number }
    lost: { count: number; amount: number }
    total_value: number
  }
  clients: { total: number; new_in_period: number }
  tasks: { open: number; overdue: number }
  sla: { breached: number; overdue: number }
  documents: { total: number; awaiting_review: number }
  money: {
    available: boolean
    reason: string
    deal_value_from_app_deals: number
    payments?: { count: number; incoming_total: number; outgoing_total: number }
    ledger?: { entries: number; debit_total: number; credit_total: number }
    taxes?: { assessments: number; pending_confirmation: number }
  }
}

function Kpi({
  label,
  value,
  hint,
  href,
  tone,
}: {
  label: string
  value: string
  hint?: string
  href: string
  tone?: 'warn' | 'plain'
}) {
  return (
    <Link
      href={href}
      className="p-4 bg-white rounded-xl border flex flex-col gap-1 hover:bg-brand-50 transition"
    >
      <div className="text-xs text-gray-600">{label}</div>
      <div className={tone === 'warn' ? 'text-2xl font-bold text-red-600' : 'text-2xl font-bold'}>
        {value}
      </div>
      {hint && <div className="text-xs text-gray-600">{hint}</div>}
    </Link>
  )
}

export default function DashboardPage() {
  const store = useAuthStore()
  const isAuthenticated = store.isAuthenticated
  const router = useRouter()
  // Auth state only exists in the browser; redirecting during the server
  // render would touch `location` and throw.
  const [mounted, setMounted] = useState(false)
  useEffect(() => setMounted(true), [])
  useEffect(() => {
    if (mounted && !isAuthenticated) router.push('/login')
  }, [mounted, isAuthenticated, router])

  const { data, isLoading, isError, error, refetch } = useQuery<Overview>({
    queryKey: ['dashboard', 'overview'],
    queryFn: () => api.get<Overview>(endpoints.dashboardOverview),
    retry: false,
    enabled: mounted && isAuthenticated,
  })

  const unauthorized = error instanceof ApiError && (error.status === 401 || error.status === 403)

  return (
    <div className="flex h-screen">
      <div className="hidden md:block shrink-0">
        <Sidebar />
      </div>
      <main className="flex-1 p-4 md:p-6 overflow-auto min-w-0">
        <div className="flex items-center justify-between mb-6 gap-4">
          <div>
            <h1 className="text-2xl font-bold">Дашборд</h1>
            {data?.scope?.visibility === 'own' && (
              <p className="text-sm text-muted-foreground mt-1" data-testid="scope-own">
                Показаны только ваши сделки, клиенты и задачи
              </p>
            )}
          </div>
          <button
            onClick={() => refetch()}
            className="px-4 py-2 border rounded-lg text-sm hover:bg-gray-50"
          >
            Обновить
          </button>
        </div>

        {isLoading && (
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {[0, 1, 2, 3, 4, 5].map((i) => (
              <div key={i} className="h-24 bg-gray-100 rounded-xl animate-pulse" />
            ))}
          </div>
        )}

        {isError && (
          <div className="p-6 bg-white rounded-xl border">
            {unauthorized ? (
              <>
                <p className="font-semibold mb-2">Нужен вход в систему</p>
                <p className="text-sm text-muted-foreground mb-4">
                  Дашборд показывает данные вашей организации, поэтому сессия обязательна.
                </p>
                <Link href="/login" className="px-4 py-2 bg-brand-600 text-white rounded-lg text-sm">
                  Войти
                </Link>
              </>
            ) : (
              <>
                <p className="font-semibold mb-2">Не удалось загрузить дашборд</p>
                <p className="text-sm text-muted-foreground mb-4">
                  {(error as Error)?.message || 'Неизвестная ошибка'}
                </p>
                <button
                  onClick={() => refetch()}
                  className="px-4 py-2 border rounded-lg text-sm hover:bg-gray-50"
                >
                  Повторить
                </button>
              </>
            )}
          </div>
        )}

        {data && (
          <>
            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-4">
              <Kpi
                label="Открытые сделки"
                value={String(data.deals.open.count)}
                hint={formatCurrency(data.deals.open.amount)}
                href="/deals"
              />
              <Kpi
                label="Клиенты"
                value={String(data.clients.total)}
                hint={`+${data.clients.new_in_period} за ${data.window_days} дн.`}
                href="/clients"
              />
              <Kpi
                label="Задачи в работе"
                value={String(data.tasks.open)}
                hint={data.tasks.overdue > 0 ? `просрочено: ${data.tasks.overdue}` : 'просрочек нет'}
                tone={data.tasks.overdue > 0 ? 'warn' : 'plain'}
                href="/operations"
              />
              <Kpi
                label="Нарушения сроков"
                value={String(data.sla.breached)}
                hint={data.sla.overdue > 0 ? `просрочено сроков: ${data.sla.overdue}` : 'в норме'}
                tone={data.sla.breached > 0 ? 'warn' : 'plain'}
                href="/operations"
              />
              <Kpi
                label="Документы на разборе"
                value={String(data.documents.awaiting_review)}
                hint={`всего: ${data.documents.total}`}
                tone={data.documents.awaiting_review > 0 ? 'warn' : 'plain'}
                href="/documents"
              />
              <Kpi
                label="Выигранные сделки"
                value={String(data.deals.won.count)}
                hint={`${formatCurrency(data.deals.won.amount)} · проиграно: ${data.deals.lost.count}`}
                href="/deals"
              />
            </div>

            <div className="mt-6 grid grid-cols-1 lg:grid-cols-3 gap-4">
              <div className="lg:col-span-2 bg-white rounded-xl border overflow-hidden">
                <div className="px-4 py-3 border-b font-semibold text-sm">Сделки по стадиям</div>
                {data.deals.by_stage.length === 0 ? (
                  <p className="p-6 text-sm text-muted-foreground">
                    Пока нет ни одной сделки. Начните с{' '}
                    <Link href="/clients" className="text-brand-600 hover:underline">
                      клиентов
                    </Link>{' '}
                    или{' '}
                    <Link href="/documents" className="text-brand-600 hover:underline">
                      загруженных документов
                    </Link>
                    .
                  </p>
                ) : (
                  <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead className="border-b bg-gray-50">
                      <tr>
                        <th className="text-left p-2 md:p-3 font-medium text-gray-700 whitespace-nowrap">Стадия</th>
                        <th className="text-right p-2 md:p-3 font-medium text-gray-700 whitespace-nowrap">Сделок</th>
                        <th className="text-right p-2 md:p-3 font-medium text-gray-700 whitespace-nowrap hidden sm:table-cell">
                          Сумма
                        </th>
                        <th className="text-left p-3 font-medium text-gray-700 w-1/3 hidden md:table-cell">
                          Доля
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.deals.by_stage.map((row) => {
                        const max = Math.max(...data.deals.by_stage.map((r) => r.count), 1)
                        return (
                          <tr key={row.stage} className="border-b last:border-0">
                            <td className="p-2 md:p-3">
                              <div title={row.stage}>{label(DEAL_STAGE, row.stage)}</div>
                              <div className="sm:hidden text-xs text-gray-600">
                                {formatCurrency(row.amount)}
                              </div>
                            </td>
                            <td className="p-2 md:p-3 text-right tabular-nums">{row.count}</td>
                            <td className="p-2 md:p-3 text-right tabular-nums hidden sm:table-cell">
                              {formatCurrency(row.amount)}
                            </td>
                            <td className="p-3 hidden md:table-cell">
                              <div className="h-2 bg-gray-100 rounded">
                                <div
                                  className="h-2 bg-brand-500 rounded"
                                  style={{ width: `${Math.round((row.count / max) * 100)}%` }}
                                />
                              </div>
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                  </div>
                )}
              </div>

              <div className="bg-white rounded-xl border p-4 flex flex-col gap-3">
                <div className="font-semibold text-sm">Деньги</div>
                <div>
                  <div className="text-xs text-muted-foreground">Стоимость сделок в CRM</div>
                  <div className="text-2xl font-bold">
                    {formatCurrency(data.money.deal_value_from_app_deals)}
                  </div>
                </div>
                {data.money.available ? (
                  <div className="grid grid-cols-2 gap-3 text-xs">
                    <div>
                      <div className="text-muted-foreground">Платежей проведено</div>
                      <div className="text-base font-semibold">
                        {data.money.payments?.count ?? 0}
                      </div>
                    </div>
                    <div>
                      <div className="text-muted-foreground">Поступило</div>
                      <div className="text-base font-semibold">
                        {formatCurrency(data.money.payments?.incoming_total ?? 0)}
                      </div>
                    </div>
                    <div>
                      <div className="text-muted-foreground">Исходящие платежи</div>
                      <div className="text-base font-semibold">
                        {formatCurrency(data.money.payments?.outgoing_total ?? 0)}
                      </div>
                    </div>
                    <div>
                      <div className="text-muted-foreground">Проводок в книге</div>
                      <div className="text-base font-semibold">
                        {data.money.ledger?.entries ?? 0}
                      </div>
                    </div>
                    <div>
                      <div className="text-muted-foreground">Налоговых решений</div>
                      <div className="text-base font-semibold">
                        {data.money.taxes?.assessments ?? 0}
                      </div>
                    </div>
                    <div>
                      <div className="text-muted-foreground">Ждут подтверждения</div>
                      <div className="text-base font-semibold">
                        {data.money.taxes?.pending_confirmation ?? 0}
                      </div>
                    </div>
                  </div>
                ) : (
                  <div className="text-xs rounded-lg bg-amber-50 border border-amber-300 text-amber-950 p-3">
                    <p className="font-semibold mb-1">Данные бухгалтерии пока недоступны</p>
                    <p className="mt-2 text-gray-700">
                      Показаны все сделки и суммы из канонической схемы; проводки, налоги и
                      бухгалтерские отчёты появятся здесь после подключения учётного контура.
                    </p>
                    <details className="mt-2 text-gray-700">
                      <summary className="cursor-pointer">Техническая причина</summary>
                      <p className="mt-1">{data.money.reason}</p>
                    </details>
                  </div>
                )}
                <div className="text-xs text-muted-foreground mt-auto">
                  Всего по всем стадиям: {formatCurrency(data.deals.total_value)}
                </div>
              </div>
            </div>
          </>
        )}
      </main>
    </div>
  )
}
