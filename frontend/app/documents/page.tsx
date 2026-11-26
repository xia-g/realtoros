'use client'
import { useQuery } from '@tanstack/react-query'
import Link from 'next/link'
import { api, endpoints } from '@lib/api-client'
import { Sidebar } from '@/components/layout/sidebar'
import type { DocumentListResponse } from '@/lib/api'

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

export default function DocumentsPage() {
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ['documents'],
    queryFn: () => api.get<DocumentListResponse>(endpoints.documents),
  })

  const docs = data?.items ?? []

  return (
    <div className="flex h-screen">
      <Sidebar />
      <main className="flex-1 p-6 overflow-auto">
        <div className="flex items-center justify-between mb-6">
          <h1 className="text-2xl font-bold">Документы</h1>
          <Link
            href="/documents/upload"
            className="px-4 py-2 bg-brand-600 text-white rounded-lg text-sm"
          >
            Загрузить документ
          </Link>
        </div>

        {isLoading && (
          <div className="space-y-3" aria-busy="true">
            {[0, 1, 2].map((i) => (
              <div key={i} className="h-16 bg-gray-100 rounded-xl animate-pulse" />
            ))}
          </div>
        )}

        {isError && (
          <div className="p-4 border border-red-200 bg-red-50 rounded-xl text-sm text-red-700">
            Не удалось загрузить список документов:{' '}
            {error instanceof Error ? error.message : 'неизвестная ошибка'}
          </div>
        )}

        {!isLoading && !isError && docs.length === 0 && (
          <div className="p-10 border border-dashed rounded-xl text-center text-sm text-gray-500">
            Документов пока нет.{' '}
            <Link href="/documents/upload" className="text-brand-600 hover:underline">
              Загрузите первый документ
            </Link>
            .
          </div>
        )}

        {!isLoading && !isError && docs.length > 0 && (
          <div className="grid grid-cols-1 gap-3">
            {docs.map((doc) => (
              <div
                key={doc.document_id}
                className="p-4 bg-white rounded-xl border flex items-center justify-between gap-4"
              >
                <div className="min-w-0">
                  <Link
                    href={'/documents/' + doc.document_id}
                    className="font-medium text-brand-600 hover:underline truncate block"
                  >
                    {doc.title || doc.file?.file_name || 'Документ #' + doc.document_id.slice(0, 8)}
                  </Link>
                  <p className="text-sm text-muted-foreground truncate">
                    {doc.document_type || '—'} · {doc.file?.file_name || '—'} ·{' '}
                    {formatBytes(doc.file?.file_size_bytes)}
                  </p>
                  {doc.deal_id && (
                    <Link
                      href={'/deals/' + doc.deal_id}
                      className="text-xs text-brand-600 hover:underline"
                    >
                      Сделка {doc.deal_id.slice(0, 8)}
                    </Link>
                  )}
                </div>
                <span
                  className={
                    'px-2 py-1 rounded-full text-xs font-medium shrink-0 ' +
                    (STATE_STYLES[doc.lifecycle_state] || 'bg-gray-100 text-gray-500')
                  }
                >
                  {doc.lifecycle_state || '—'}
                </span>
              </div>
            ))}
          </div>
        )}
      </main>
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
