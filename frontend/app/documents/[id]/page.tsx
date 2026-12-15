'use client'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import Link from 'next/link'
import { useParams } from 'next/navigation'
import { useState, type ReactNode } from 'react'
import { Sidebar } from '@/components/layout/sidebar'
import {
  getDocument,
  getDocumentStatus,
  listDeals,
  promoteDocumentToDeal,
} from '@/lib/api'
import { label } from '@/lib/i18n'
import { DOCUMENT_LIFECYCLE } from '@/lib/i18n/codes'

const STATE_STYLES: Record<string, string> = {
  UPLOADED: 'bg-gray-100 text-gray-700',
  VALIDATED: 'bg-sky-100 text-sky-700',
  ACCEPTED: 'bg-blue-100 text-blue-700',
  PROCESSING: 'bg-yellow-100 text-yellow-700',
  ANALYZED: 'bg-purple-100 text-purple-700',
  READY: 'bg-green-100 text-green-700',
  ROUTED: 'bg-indigo-100 text-indigo-700',
  ARCHIVED: 'bg-gray-200 text-gray-600',
}

export default function DocumentDetailPage() {
  const params = useParams()
  const docId = params.id as string
  const queryClient = useQueryClient()

  const {
    data: doc,
    isLoading,
    isError,
    error,
  } = useQuery({
    queryKey: ['document', docId],
    queryFn: () => getDocument(docId),
    retry: 1,
  })

  const { data: status } = useQuery({
    queryKey: ['document-status', docId],
    queryFn: () => getDocumentStatus(docId),
    retry: 1,
  })

  const { data: deals } = useQuery({
    queryKey: ['deals', 'document-promote'],
    queryFn: () => listDeals(),
    enabled: !!doc && !doc.deal_id,
  })

  const [selectedDeal, setSelectedDeal] = useState('')
  const [promoteMessage, setPromoteMessage] = useState<string | null>(null)

  const promote = useMutation({
    mutationFn: (dealId: string) => promoteDocumentToDeal(docId, dealId),
    onSuccess: (res) => {
      setPromoteMessage(
        res.status === 'already_promoted'
          ? 'Документ уже привязан к этой сделке'
          : 'Документ привязан к сделке'
      )
      queryClient.invalidateQueries({ queryKey: ['document', docId] })
      queryClient.invalidateQueries({ queryKey: ['documents'] })
    },
    onError: (err) => {
      setPromoteMessage(
        err instanceof Error && err.message
          ? humanizePromoteError(err.message)
          : 'Не удалось привязать документ к сделке'
      )
    },
  })

  if (isLoading) {
    return (
      <div className="flex h-screen">
        <Sidebar />
        <main className="flex-1 p-6">
          <div className="animate-pulse space-y-4" aria-busy="true">
            <div className="h-8 bg-gray-200 rounded w-64" />
            <div className="h-40 bg-gray-100 rounded" />
            <div className="h-40 bg-gray-100 rounded" />
          </div>
        </main>
      </div>
    )
  }

  if (isError || !doc) {
    return (
      <div className="flex h-screen">
        <Sidebar />
        <main className="flex-1 p-6">
          <Link href="/documents" className="text-sm text-gray-500 hover:text-brand-600">
            &larr; Документы
          </Link>
          <p className="text-red-500 mt-4">
            Документ не найден
            {error instanceof Error ? `: ${error.message}` : ''}
          </p>
        </main>
      </div>
    )
  }

  const state = status?.lifecycle_state || doc.lifecycle_state || '—'

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 overflow-auto">
        <div className="max-w-3xl mx-auto p-6 space-y-6">
          <div>
            <Link href="/documents" className="text-sm text-gray-500 hover:text-brand-600">
              &larr; Документы
            </Link>
            <div className="flex items-center gap-3 mt-1">
              <h1 className="text-2xl font-bold">📄 {doc.title || doc.file.file_name}</h1>
              <span
                className={
                  'px-2 py-0.5 rounded-full text-xs font-medium ' +
                  (STATE_STYLES[state] || 'bg-gray-100 text-gray-500')
                }
              >
                {label(DOCUMENT_LIFECYCLE, state)}
              </span>
            </div>
            <p className="text-sm text-gray-500 mt-1">
              {doc.document_type || '—'} · версия {doc.version} · загружен{' '}
              {formatDate(doc.created_at)}
            </p>
          </div>

          <section className="border rounded-xl bg-white p-4">
            <h2 className="text-sm font-semibold mb-3">Файл</h2>
            <dl className="grid grid-cols-1 md:grid-cols-2 gap-2 text-sm">
              <Field label="Имя файла" value={doc.file.file_name || '—'} />
              <Field label="Размер" value={formatBytes(doc.file.file_size_bytes)} />
              <Field label="Тип" value={doc.file.mime_type || '—'} />
              <Field
                label="SHA-256"
                value={
                  <code className="text-xs" title={doc.file.sha256_hash}>
                    {doc.file.sha256_hash ? doc.file.sha256_hash.slice(0, 16) + '…' : '—'}
                  </code>
                }
              />
            </dl>
          </section>

          <section className="border rounded-xl bg-white p-4">
            <h2 className="text-sm font-semibold mb-3">Связанные объекты</h2>
            <dl className="grid grid-cols-1 md:grid-cols-2 gap-2 text-sm">
              <Field
                label="Сделка"
                value={
                  doc.deal_id ? (
                    <Link
                      href={'/deals/' + doc.deal_id}
                      className="text-brand-600 hover:underline"
                    >
                      {doc.deal_id}
                    </Link>
                  ) : (
                    'не привязан'
                  )
                }
              />
              <Field label="Объект" value={doc.property_id || '—'} />
              <Field label="Клиент" value={doc.client_id || '—'} />
              <Field
                label="Доступные переходы"
                value={status?.allowed_transitions?.map((s) => label(DOCUMENT_LIFECYCLE, s)).join(', ') || '—'}
              />
            </dl>
          </section>

          {!doc.deal_id && (
            <section
              className="border rounded-xl bg-white p-4"
              data-testid="promote-to-deal"
            >
              <h2 className="text-sm font-semibold mb-1">Привязать к сделке</h2>
              <p className="text-xs text-gray-500 mb-3">
                Документ станет частью выбранной сделки. Повторная привязка к той же
                сделке безопасна (идемпотентна).
              </p>
              <div className="flex flex-col sm:flex-row gap-2">
                <select
                  aria-label="Сделка"
                  value={selectedDeal}
                  onChange={(e) => setSelectedDeal(e.target.value)}
                  className="flex-1 text-sm border rounded-lg p-2"
                >
                  <option value="">Выберите сделку</option>
                  {(deals?.items ?? []).map((deal) => (
                    <option key={deal.id} value={deal.id}>
                      {deal.deal_number || deal.title || deal.id.slice(0, 8)}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  disabled={!selectedDeal || promote.isPending}
                  onClick={() => {
                    setPromoteMessage(null)
                    promote.mutate(selectedDeal)
                  }}
                  className="px-4 py-2 bg-brand-600 text-white rounded-lg text-sm disabled:opacity-50"
                >
                  {promote.isPending ? 'Привязка…' : 'Привязать'}
                </button>
              </div>
              {deals && deals.items.length === 0 && (
                <p className="text-xs text-amber-700 mt-2">
                  Доступных сделок нет. Создайте сделку, чтобы привязать документ.
                </p>
              )}
              {promoteMessage && (
                <p className="text-sm mt-2 text-gray-700" role="status">
                  {promoteMessage}
                </p>
              )}
            </section>
          )}
        </div>
      </main>
    </div>
  )
}

function Field({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-3 py-1 border-b border-gray-50 last:border-0">
      <dt className="text-gray-500 shrink-0">{label}</dt>
      <dd className="font-medium text-right break-all">{value}</dd>
    </div>
  )
}

function formatBytes(bytes: number | undefined): string {
  if (!bytes || bytes <= 0) return '—'
  const units = ['Б', 'КБ', 'МБ', 'ГБ']
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${value.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`
}

function formatDate(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleString('ru-RU')
}

function humanizePromoteError(raw: string): string {
  try {
    const parsed = JSON.parse(raw)
    const code = parsed?.error?.code
    const message = parsed?.error?.message
    const map: Record<string, string> = {
      NOT_FOUND: 'Документ или сделка не найдены',
      CONFLICT: 'Документ уже привязан к другой сделке',
      VALIDATION_ERROR: 'Проверьте выбранную сделку',
    }
    if (code && map[code]) return map[code]
    if (message) return String(message)
  } catch {
    // Not JSON — fall through.
  }
  return raw
}
