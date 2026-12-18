'use client'

import { useEffect, useState } from 'react'
import { Sidebar } from '@/components/layout/sidebar'
import { authFetch } from '@/lib/api-client'

type Summary = {
  date_from: string
  date_to: string
  income: string
  refunds: string
  expense: string
  usn_tax_base: string
  excluded: string
  pending_confirmation_count: number
}

function iso(d: Date) {
  return d.toISOString().slice(0, 10)
}

function fmt(v: string | number) {
  const n = Number(v)
  return Number.isFinite(n)
    ? n.toLocaleString('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    : '0,00'
}

export default function TaxSummaryPage() {
  const now = new Date()
  const [dateFrom, setDateFrom] = useState(iso(new Date(now.getFullYear(), now.getMonth(), 1)))
  const [dateTo, setDateTo] = useState(iso(now))
  const [summary, setSummary] = useState<Summary | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const load = async () => {
    setLoading(true)
    setError('')
    try {
      const token =
        typeof window !== 'undefined'
          ? JSON.parse(localStorage.getItem('realtor-auth') || '{}')?.state?.token
          : null
      const headers: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {}
      const resp = await authFetch(
        `/api/v1/reports/tax-summary?date_from=${dateFrom}&date_to=${dateTo}`,
        { headers }
      )
      const data = await resp.json().catch(() => ({}))
      if (!resp.ok) {
        const detail = data?.detail
        const msg =
          typeof detail === 'string'
            ? detail
            : detail?.error?.code || detail?.error?.message || `HTTP ${resp.status}`
        throw new Error(msg)
      }
      setSummary(data)
    } catch (e: any) {
      setError(e.message || 'Ошибка загрузки')
      setSummary(null)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dateFrom, dateTo])

  const cards: Array<{ label: string; value: string; hint?: string }> = summary
    ? [
        { label: 'Доходы', value: `${fmt(summary.income)} ₽` },
        { label: 'Возвраты', value: `${fmt(summary.refunds)} ₽` },
        { label: 'Расходы', value: `${fmt(summary.expense)} ₽` },
        { label: 'Налоговая база УСН', value: `${fmt(summary.usn_tax_base)} ₽` },
        { label: 'Исключено', value: `${fmt(summary.excluded)} ₽` },
        {
          label: 'Требуют подтверждения',
          value: String(summary.pending_confirmation_count ?? 0),
          hint: 'Платежи со статусом pending_confirmation не входят в расчёт',
        },
      ]
    : []

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6 overflow-auto">
        <h1 className="text-2xl font-bold mb-1">Налоговая сводка</h1>
        <p className="text-sm text-gray-500 mb-4">
          Доходы, расходы и база УСН из активных налоговых квалификаций платежей
        </p>
        <div className="flex flex-wrap gap-3 mb-4">
          <label className="text-sm">
            Период с{' '}
            <input
              type="date"
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
              className="border rounded px-2 py-1 ml-1"
            />
          </label>
          <label className="text-sm">
            по{' '}
            <input
              type="date"
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
              className="border rounded px-2 py-1 ml-1"
            />
          </label>
        </div>
        {error && (
          <div className="bg-red-50 border border-red-200 text-red-700 rounded-xl p-3 mb-4 text-sm">
            {error === 'DATE_TO_BEFORE_DATE_FROM' ? 'Дата окончания раньше даты начала' : error}
          </div>
        )}
        {loading ? (
          <div className="text-gray-500">Загрузка...</div>
        ) : summary ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
            {cards.map((c) => (
              <div key={c.label} className="bg-white rounded-xl border p-4">
                <div className="text-xs text-gray-500 mb-1">{c.label}</div>
                <div className="text-xl font-semibold">{c.value}</div>
                {c.hint && <div className="text-xs text-gray-400 mt-1">{c.hint}</div>}
              </div>
            ))}
          </div>
        ) : (
          !error && <div className="text-gray-500">Данных за период нет</div>
        )}
      </main>
    </div>
  )
}
