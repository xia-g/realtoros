'use client'

import { useEffect, useState } from 'react'
import { Sidebar } from '@/components/layout/sidebar'
import { authFetch } from '@/lib/api-client'
import { label } from '@/lib/i18n'
import { DEAL_STAGE, type DealStage } from '@/lib/i18n/codes'

type MissingDeal = {
  deal_id: string
  deal_number: string
  deal_stage: string
  missing: { requirement_id: string; label: string; document_type: string; status: string }[]
}

type UpcomingItem = {
  id: string
  company_name?: string
  obligation_type: string
  title: string
  amount: string | number
  due_date: string
  status: string
  calendar_status?: string
}

const TYPE_LABEL: Record<string, string> = {
  vat_payable: 'НДС к уплате',
  vat_deduction: 'НДС к вычету',
  tax_usn: 'УСН',
  tax_property: 'Налог на имущество',
  tax_land: 'Земельный налог',
  insurance: 'Страховые взносы',
  salary_tax: 'НДФЛ',
  loan_payment: 'Платёж по кредиту',
  rent: 'Аренда',
  utility: 'Коммунальные',
  counterparty: 'Контрагенту',
  other: 'Прочее',
}

export default function SchedulerPage() {
  const [days, setDays] = useState(30)
  const [items, setItems] = useState<UpcomingItem[]>([])
  const [missingDeals, setMissingDeals] = useState<MissingDeal[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    const token =
      typeof window !== 'undefined'
        ? JSON.parse(localStorage.getItem('realtor-auth') || '{}')?.state?.token
        : null
    const headers: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {}
    setLoading(true)
    setError('')
    authFetch(`/api/v1/obligations/overdue?days=${days}`, { headers })
      .then(async (r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`)
        return r.json()
      })
      .then((data) => setItems(Array.isArray(data) ? data : []))
      .catch((e: any) => setError(e.message || 'Ошибка загрузки'))
      .finally(() => setLoading(false))
    authFetch('/api/v1/deals/missing-documents', { headers })
      .then((r) => (r.ok ? r.json() : { deals: [] }))
      .then((data) => setMissingDeals(Array.isArray(data?.deals) ? data.deals : []))
      .catch(() => setMissingDeals([]))
  }, [days])

  const overdue = items.filter((i) => i.calendar_status === 'overdue')
  const upcoming = items.filter((i) => i.calendar_status !== 'overdue')

  const renderRow = (item: UpcomingItem) => (
    <tr key={item.id} className="border-t">
      <td className="p-2 whitespace-nowrap">{item.due_date}</td>
      <td className="p-2">{item.company_name || '—'}</td>
      <td className="p-2">{TYPE_LABEL[item.obligation_type] || item.obligation_type}</td>
      <td className="p-2">{item.title}</td>
      <td className="p-2 whitespace-nowrap text-right">
        {Number(item.amount || 0).toLocaleString('ru-RU', { minimumFractionDigits: 2 })} ₽
      </td>
      <td className="p-2 whitespace-nowrap">
        {item.calendar_status === 'overdue' ? (
          <span className="text-red-700 font-medium">просрочено</span>
        ) : (
          <span className="text-amber-700">скоро</span>
        )}
      </td>
    </tr>
  )

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6 overflow-auto">
        <div className="flex items-center justify-between mb-6">
          <div>
            <h1 className="text-2xl font-bold">Шедулер</h1>
            <p className="text-sm text-gray-500">
              Ближайшие события по всей организации (все компании)
            </p>
          </div>
          <select
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
            className="border rounded-lg px-3 py-2 text-sm"
          >
            <option value={7}>7 дней</option>
            <option value={14}>14 дней</option>
            <option value={30}>30 дней</option>
            <option value={90}>90 дней</option>
          </select>
        </div>

        {error && (
          <div className="bg-red-50 border border-red-200 text-red-700 rounded-xl p-4 mb-4 text-sm">
            {error}
          </div>
        )}
        {loading ? (
          <div className="text-gray-500">Загрузка...</div>
        ) : items.length === 0 ? (
          <div className="bg-white rounded-xl border p-6 text-gray-500">
            На ближайшие {days} дней событий нет
          </div>
        ) : (
          <div className="space-y-6">
            {overdue.length > 0 && (
              <section className="bg-white rounded-xl border p-4">
                <h2 className="text-lg font-semibold text-red-700 mb-3">
                  Просрочено ({overdue.length})
                </h2>
                <div className="overflow-auto">
                  <table className="min-w-full text-sm">
                    <tbody>{overdue.map(renderRow)}</tbody>
                  </table>
                </div>
              </section>
            )}
            <section className="bg-white rounded-xl border p-4">
              <h2 className="text-lg font-semibold mb-3">
                Ближайшие события ({upcoming.length})
              </h2>
              <div className="overflow-auto">
                <table className="min-w-full text-sm">
                  <thead>
                    <tr className="text-left text-gray-500">
                      <th className="p-2">Срок</th>
                      <th className="p-2">Компания</th>
                      <th className="p-2">Тип</th>
                      <th className="p-2">Название</th>
                      <th className="p-2 text-right">Сумма</th>
                      <th className="p-2">Статус</th>
                    </tr>
                  </thead>
                  <tbody>{upcoming.map(renderRow)}</tbody>
                </table>
              </div>
            </section>
          </div>
        )}

        {missingDeals.length > 0 && (
          <section className="bg-white rounded-xl border p-4 mt-6">
            <h2 className="text-lg font-semibold text-amber-800 mb-1">
              Не хватает документов по сделкам ({missingDeals.length})
            </h2>
            <p className="text-sm text-gray-500 mb-3">
              Запросите у клиента недостающие документы
            </p>
            <div className="space-y-3">
              {missingDeals.map((deal) => (
                <div key={deal.deal_id} className="border rounded-lg p-3 text-sm">
                  <a href={`/deals/${deal.deal_id}`} className="font-medium text-blue-700">
                    Сделка {deal.deal_number || deal.deal_id.slice(0, 8)} · {label(DEAL_STAGE, deal.deal_stage as DealStage)}
                  </a>
                  <ul className="mt-2 flex flex-wrap gap-2">
                    {deal.missing.map((m, i) => (
                      <li
                        key={`${m.requirement_id}-${i}`}
                        className="bg-amber-50 border border-amber-200 rounded px-2 py-1"
                      >
                        {m.label || m.document_type || 'Документ'}
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          </section>
        )}
      </main>
    </div>
  )
}
