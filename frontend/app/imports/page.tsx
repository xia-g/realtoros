'use client'

import { useState } from 'react'
import { Sidebar } from '@/components/layout/sidebar'
import { toast } from 'sonner'
import { authFetch, uploadMultipart } from '@/lib/api-client'

type StatementRow = {
  number: number
  operation_date: string
  document_number: string
  purpose: string
  counterparty: string
  contract_number: string
  debit: string
  credit: string
}

export default function ImportsPage() {
  const [file, setFile] = useState<File | null>(null)
  const [importing, setImporting] = useState(false)
  const [jobId, setJobId] = useState<string | null>(null)
  const [result, setResult] = useState<any>(null)
  const [rows, setRows] = useState<StatementRow[]>([])
  const [touched, setTouched] = useState(false)

  const pollJob = async (id: string) => {
    for (let i = 0; i < 120; i++) {
      await new Promise((r) => setTimeout(r, 3000))
      const resp = await authFetch(`/api/v1/upload/job/${id}`)
      if (!resp.ok) {
        if (i < 3) continue
        throw new Error(`Ошибка сервера: ${resp.status}`)
      }
      const data = await resp.json()
      if (data.status === 'completed') {
        setResult(data)
        const application = data?.application
        const previewRows =
          application?.statement?.preview?.rows ?? data?.statement?.preview?.rows ?? null
        if (Array.isArray(previewRows)) {
          setRows(previewRows)
          setTouched(false)
        }
        return data
      }
      if (data.status === 'error' || data.status === 'failed' || data.status === 'unknown') {
        throw new Error(data.error || 'Ошибка распознавания')
      }
    }
    throw new Error('Превышено время ожидания распознавания')
  }

  const doImport = async () => {
    if (!file) return
    setImporting(true)
    setResult(null)
    setRows([])
    setTouched(false)
    try {
      const fd = new FormData()
      fd.append('file', file)
      const up = await uploadMultipart<any>('/api/v1/upload/document', fd)
      setJobId(up.job_id)
      const data = await pollJob(up.job_id)
      const status = data?.application?.status
      if (status === 'statement_preview') toast.success('Выписка распознана, проверьте строки')
      else toast.message('Документ распознан')
    } catch (e: any) {
      toast.error(e.message)
    } finally {
      setImporting(false)
    }
  }

  const updateRow = (index: number, key: keyof StatementRow, value: string) => {
    setTouched(true)
    setRows((prev) => prev.map((row, i) => (i === index ? { ...row, [key]: value } : row)))
  }

  const addRow = () => {
    setTouched(true)
    setRows((prev) => [
      ...prev,
      {
        number: (prev[prev.length - 1]?.number || 0) + 1,
        operation_date: '',
        document_number: '',
        purpose: '',
        counterparty: '',
        contract_number: '',
        debit: '0',
        credit: '0',
      },
    ])
  }

  const removeRow = (index: number) => {
    setTouched(true)
    setRows((prev) => prev.filter((_, i) => i !== index))
  }

  const saveRows = async () => {
    if (!jobId) return
    const resp = await authFetch(`/api/v1/upload/job/${jobId}/statement`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ rows }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      const detail = typeof data?.detail === 'string' ? data.detail : `HTTP ${resp.status}`
      toast.error(detail)
      return false
    }
    toast.success('Строки выписки сохранены')
    return true
  }

  const applyStatement = async () => {
    if (!jobId) return
    setImporting(true)
    try {
      if (touched) {
        const ok = await saveRows()
        if (!ok) return
      }
      const resp = await authFetch(`/api/v1/upload/job/${jobId}/apply`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'create_deal' }),
      })
      const data = await resp.json().catch(() => ({}))
      if (!resp.ok) {
        const detail = typeof data?.detail === 'string' ? data.detail : `HTTP ${resp.status}`
        toast.error(detail)
        return
      }
      toast.success('Выписка проведена в бухгалтерию')
      setResult((prev: any) => ({ ...prev, application: data }))
    } catch (e: any) {
      toast.error(e.message)
    } finally {
      setImporting(false)
    }
  }

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6 overflow-auto">
        <h1 className="text-2xl font-bold mb-6">Импорт банковской выписки</h1>
        <div className="bg-white rounded-xl border p-6 mb-6">
          <label className="block text-sm font-medium mb-2">Файл выписки (PDF с текстовым слоем)</label>
          <input
            type="file"
            accept=".pdf,.txt,.csv"
            onChange={(e) => setFile(e.target.files?.[0] || null)}
            className="block w-full text-sm border rounded-lg p-2 mb-4"
          />
          <button
            onClick={doImport}
            disabled={importing || !file}
            className="px-4 py-2 bg-blue-600 text-white rounded-lg text-sm disabled:opacity-50"
          >
            {importing ? 'Распознаём...' : 'Распознать выписку'}
          </button>
        </div>

        {result?.application?.status === 'statement_preview' && (
          <div className="bg-white rounded-xl border p-6 mb-6">
            <div className="flex items-center justify-between mb-3">
              <h2 className="text-lg font-semibold">Проверьте и при необходимости исправьте строки</h2>
              <button onClick={addRow} className="text-sm text-blue-600">+ строка</button>
            </div>
            <p className="text-sm text-gray-500 mb-3">
              Счёт: {result.application.statement?.account_number || '—'} · строк:{' '}
              {rows.length} · нажмите «Провести», чтобы записать операции в бухгалтерию и связать со сделками.
            </p>
            <div className="overflow-auto">
              <table className="min-w-full text-xs">
                <thead>
                  <tr className="text-left text-gray-500">
                    <th className="p-1">№</th>
                    <th className="p-1">Дата</th>
                    <th className="p-1">Назначение</th>
                    <th className="p-1">Контрагент</th>
                    <th className="p-1">Договор</th>
                    <th className="p-1">Дебет</th>
                    <th className="p-1">Кредит</th>
                    <th className="p-1" />
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row, i) => (
                    <tr key={i} className="border-t">
                      <td className="p-1">
                        <input
                          className="w-10 border rounded px-1 py-0.5"
                          value={row.number}
                          onChange={(e) => updateRow(i, 'number', e.target.value as any)}
                        />
                      </td>
                      <td className="p-1">
                        <input
                          className="w-24 border rounded px-1 py-0.5"
                          placeholder="дд.мм.гггг"
                          value={row.operation_date}
                          onChange={(e) => updateRow(i, 'operation_date', e.target.value)}
                        />
                      </td>
                      <td className="p-1">
                        <input
                          className="w-56 border rounded px-1 py-0.5"
                          value={row.purpose}
                          onChange={(e) => updateRow(i, 'purpose', e.target.value)}
                        />
                      </td>
                      <td className="p-1">
                        <input
                          className="w-36 border rounded px-1 py-0.5"
                          value={row.counterparty}
                          onChange={(e) => updateRow(i, 'counterparty', e.target.value)}
                        />
                      </td>
                      <td className="p-1">
                        <input
                          className="w-24 border rounded px-1 py-0.5"
                          value={row.contract_number}
                          onChange={(e) => updateRow(i, 'contract_number', e.target.value)}
                        />
                      </td>
                      <td className="p-1">
                        <input
                          className="w-24 border rounded px-1 py-0.5"
                          value={row.debit}
                          onChange={(e) => updateRow(i, 'debit', e.target.value)}
                        />
                      </td>
                      <td className="p-1">
                        <input
                          className="w-24 border rounded px-1 py-0.5"
                          value={row.credit}
                          onChange={(e) => updateRow(i, 'credit', e.target.value)}
                        />
                      </td>
                      <td className="p-1">
                        <button onClick={() => removeRow(i)} className="text-red-600">×</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="flex gap-2 mt-4">
              <button
                onClick={saveRows}
                disabled={importing}
                className="px-4 py-2 border rounded-lg text-sm"
              >
                Сохранить правки
              </button>
              <button
                onClick={applyStatement}
                disabled={importing}
                className="px-4 py-2 bg-green-600 text-white rounded-lg text-sm"
              >
                Провести
              </button>
            </div>
          </div>
        )}

        {result && (
          <div className="bg-white rounded-xl border p-6">
            <pre className="text-xs bg-gray-50 p-3 rounded-lg overflow-auto">
              {JSON.stringify(result.application ?? result, null, 2)}
            </pre>
          </div>
        )}
      </main>
    </div>
  )
}
