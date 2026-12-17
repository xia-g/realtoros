'use client'

import { useEffect, useState } from 'react'
import { Sidebar } from '@/components/layout/sidebar'
import { authFetch } from '@/lib/api-client'

type Row = {
  account_code: string
  name_ru: string
  opening_balance: number
  debit_turnover: number
  credit_turnover: number
  closing_balance: number
}

function iso(d: Date) {
  return d.toISOString().slice(0, 10)
}

function fmt(v: number) {
  return v.toLocaleString('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

export default function TurnoverBalancePage() {
  const now = new Date()
  const [dateFrom, setDateFrom] = useState(iso(new Date(now.getFullYear(), now.getMonth(), 1)))
  const [dateTo, setDateTo] = useState(iso(now))
  const [rows, setRows] = useState<Row[]>([])
  const [totals, setTotals] = useState<{ debit_turnover: number; credit_turnover: number; balanced: boolean } | null>(null)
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
        `/api/v1/reports/turnover-balance?date_from=${dateFrom}&date_to=${dateTo}`,
        { headers }
      )
      const data = await resp.json().catch(() => ({}))
      if (!resp.ok) throw new Error(typeof data?.detail === 'string' ? data.detail : `HTTP ${resp.status}`)
      setRows(data.rows || [])
      setTotals(data.totals || null)
    } catch (e: any) {
      setError(e.message || 'Ошибка загрузки')
      setRows([])
      setTotals(null)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dateFrom, dateTo])

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6 overflow-auto">
        <h1 className="text-2xl font-bold mb-1">Оборотно-сальдовая ведомость</h1>
        <p className="text-sm text-gray-500 mb-4">
          По проводкам главной книги (включая банковские выписки)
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
            {error}
          </div>
        )}
        <div className="bg-white rounded-xl border p-4 overflow-auto">
          {loading ? (
            <div className="text-gray-500">Загрузка...</div>
          ) : rows.length === 0 ? (
            <div className="text-gray-500">Проводок за период нет</div>
          ) : (
            <table className="min-w-full text-sm">
              <thead>
                <tr className="text-left text-gray-500">
                  <th className="p-2">Счёт</th>
                  <th className="p-2">Название</th>
                  <th className="p-2 text-right">Сальдо начало</th>
                  <th className="p-2 text-right">Дебет</th>
                  <th className="p-2 text-right">Кредит</th>
                  <th className="p-2 text-right">Сальдо конец</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.account_code} className="border-t">
                    <td className="p-2 font-medium">{r.account_code}</td>
                    <td className="p-2">{r.name_ru || '—'}</td>
                    <td className="p-2 text-right">{fmt(r.opening_balance)}</td>
                    <td className="p-2 text-right">{fmt(r.debit_turnover)}</td>
                    <td className="p-2 text-right">{fmt(r.credit_turnover)}</td>
                    <td className="p-2 text-right">{fmt(r.closing_balance)}</td>
                  </tr>
                ))}
                {totals && (
                  <tr className="border-t font-semibold">
                    <td className="p-2" colSpan={3}>
                      Итого {totals.balanced ? '(дебет = кредит)' : '(не сходится!)'}
                    </td>
                    <td className="p-2 text-right">{fmt(totals.debit_turnover)}</td>
                    <td className="p-2 text-right">{fmt(totals.credit_turnover)}</td>
                    <td className="p-2" />
                  </tr>
                )}
              </tbody>
            </table>
          )}
        </div>
      </main>
    </div>
  )
}
